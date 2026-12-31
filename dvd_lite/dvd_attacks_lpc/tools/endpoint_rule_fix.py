"""
EVAL_CRITERIA §37b: the Wi-Fi attacker's endpoint rule with the fingerprint branch of tifs/testbed.learned_endpoints.

tifs/scenario_runner.learned_wifi_endpoints says it applies the "Same rule as learned_endpoints", but it lacks the
fingerprinting branch (ATT_FINGERPRINT=1, EVAL_CRITERIA §16/§25d) that learned_endpoints has: a port that answered
with a valid MAVLink frame is the MAVLink endpoint, a port that answered HTTP is the web UI.  With both port hops
on, the Wi-Fi member therefore took the lowest unknown high port for MAVLink (often the moved web port) although its
own recon had fingerprinted the right port (§37: 88/114 PPO-arm attempts).  learned_wifi_endpoints_fp keeps the
Wi-Fi host filter and the host order of the original (published address last) and adds the branch.  install()
replaces the module attribute that run_steps looks up, so scenario_runner.py itself is not edited.
"""
from typing import Dict


def _cc_host(host, cc):
    return host == cc or (host.startswith("192.168.13.") and 150 <= int(host.rsplit(".", 1)[1]) <= 199)


def learned_wifi_endpoints_fp(log: Dict, known: Dict) -> Dict:
    from tifs import scenario_runner as sr
    from tifs.config import CC_WIFI_IP
    known = sr.__dict__["_orig_learned_wifi_endpoints"](log, known)
    # the same branch as tifs/testbed.learned_endpoints, on the hosts the Wi-Fi rule accepts, published address last
    for key, field, fmt in (("ATT_ROUTER", "mavlink_ports", "tcp:{h}:{p}"), ("ATT_WEB", "http_ports",
                                                                             "http://{h}:{p}/login")):
        hosts = [(h, ps) for h, ps in (log.get(field) or {}).items() if ps and _cc_host(h, CC_WIFI_IP)]
        hosts.sort(key=lambda hp: hp[0] == CC_WIFI_IP)
        for h, ps in hosts:
            known[key] = fmt.format(h=h, p=ps[0])
    return known


def install():
    from tifs import scenario_runner as sr
    if "_orig_learned_wifi_endpoints" not in sr.__dict__:
        sr._orig_learned_wifi_endpoints = sr.learned_wifi_endpoints
        sr.learned_wifi_endpoints = learned_wifi_endpoints_fp
    return sr
