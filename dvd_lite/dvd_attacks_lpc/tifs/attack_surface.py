"""Attack-surface and reconnaissance model of the trace-replay simulator (2026-12-23, docs/ATTACK_SURFACE_MODEL.md).

Why: the registered attacker learns the drone's endpoints with one nmap run (top-251 ports plus a fixed service
list, cti/attack_lib.py recon_scan) and identifies MAVLink by PORT NUMBER (tifs/testbed.py unknown_mav_port: the
lowest unknown high port).  The DVD reconnaissance scenarios it is meant to follow do neither:
  - Protocol Fingerprinting identifies MAVLink by its magic byte (0xFE v1 / 0xFD v2) and system/component IDs,
    not by the port it listens on;
  - Drone Discovery scans `-p 1-16000` and notes that MAVLink can use arbitrary ports;
  - Packet Sniffing / Drone GPS & Telemetry Detection are passive (Wireshark on the link): the attacker sends nothing
    to the companion computer, so a network CTI sensor sees nothing either.
(DVD wiki, github.com/nicholasaleks/Damn-Vulnerable-Drone/wiki, read at wiki commit 61a67e0.)

Model.  Following the attack-surface metric of Manadhata & Wing (IEEE TSE 37(3), 2011: entry points, channels, data
items) and the configuration-space view of MTD (Zhuang, DeLoach & Ou, ACM MTD 2014, doi 10.1145/2663474.2663479:
MTD changes configuration parameters so that the attacker's knowledge of them becomes stale), the surface is a set
of DIMENSIONS the attacker must know to use a technique; each MTD mechanism invalidates some of them:

    dimension            learned by (DVD recon scenario)                         invalidated by
    link credential      Wifi Analysis & Cracking                                wifi_psk_rot, wifi_chan_hop
    host address         Drone / Companion Computer Discovery, Packet Sniffing   ip_shuffle
    MAVLink endpoint     Drone Discovery + Protocol Fingerprinting, Sniffing     mav_port_hop (mav_decoy redirects)
    web / SSH service    Companion Computer Discovery                            web_port_hop
    telemetry stream     Drone GPS & Telemetry Detection                         fc_stream_div

The simulator keeps the attacker's knowledge as the time it last learned each endpoint (the timing race of
mtd/multi_mtd_ppo.py TraceEnv.timing_stale).  A profile below fixes HOW it learns: active or passive, which ports an
active scan covers, how MAVLink is identified, what it knows before any recon, and whether a re-scan after a failed
step widens to all ports.  Profiles are fixed before any policy comparison; every value carries its source, marked
"measured" (testbed file), "literature" (reference) or "assumption" (stated, with the sensitivity to run).

The registered attacker stays selectable (profile None / "registered"), so the old and new models can be compared.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Dict, Optional

# hop ports of tifs/hop.py (20000 + HMAC mod 40000) and of the unscheduled hop in mtd_internal/multi_mtd.py
# (random.randrange(20000, 60000)): [20000, 60000)
HOP_PORTS = (20000, 60000)
ALL_PORTS = (1, 65536)

WIKI = "DVD wiki (github.com/nicholasaleks/Damn-Vulnerable-Drone/wiki, commit 61a67e0)"

PROFILES: Dict[str, Dict] = {
    # Outsider on the wired / joined segment, active reconnaissance as the DVD Drone Discovery and Protocol
    # Fingerprinting scenarios describe it.
    "outsider_active": {
        "recon": "active",
        "scan_ports": [1, 65536],
        "rescan_ports": [1, 65536],
        "identify": "fingerprint",
        "prior_default_endpoints": True,
        "retry_relearn": True,
        "cti_during_recon": "visible",
        "standing": "outsider",
        "source": {
            "recon": f"literature: {WIKI}, Reconnaissance > Drone Discovery (nmap host + port scan)",
            "scan_ports": "measured: the testbed attacker's recon includes a CC 1-65535 SYN scan (-T5 --min-rate "
                          "5000) in 281/281 closed-loop-2 runs, initial scan median 36.7 s "
                          "(docs/RECON_AS_IMPLEMENTED.md); the DVD wiki's 1-16000 is profile outsider_wiki_range",
            "rescan_ports": "measured: every re-scan is a full re-scan, median 36.8 s (docs/RECON_AS_IMPLEMENTED.md)",
            "identify": f"literature: {WIKI}, Protocol Fingerprinting (MAVLink magic byte 0xFE/0xFD, sys/comp ID)",
            "prior_default_endpoints": f"literature: {WIKI}, Drone Discovery lists the commonly used MAVLink ports "
                                       "(5760, 5762, 5763, 14550, ...); flows that start without recon use them",
            "retry_relearn": "model: a re-scan rescues a blocked step only if it finds the moved endpoint (the same "
                             "P(learn) as the first recon, at the re-scan's port range)",
            "cti_during_recon": "measured: the recorded recon windows are active nmap scans the CTI classifies",
            "standing": "testbed: not allow-listed, so ip_shuffle also races it (EXPERIMENT_AUDIT, OVERNIGHT_LOG 12:45)",
        },
    },
    # The DVD wiki's literal Drone Discovery scan (1-16000): it never reaches the hop range; a re-scan after a
    # failed step widens to all ports.  Sensitivity profile (the testbed attacker scans all ports).
    "outsider_wiki_range": None,
    # PSK-holding member on the Wi-Fi link that learns the endpoints from the GCS <-> CC traffic (DVD Packet
    # Sniffing / Telemetry Detection); sends nothing during recon.
    "member_passive": {
        "recon": "passive",
        "identify": "fingerprint",
        "prior_default_endpoints": True,
        "retry_relearn": True,
        "cti_during_recon": "invisible",
        "standing": "member",
        "observe_delay_samples": None,          # filled from results/mtd_observe/observe_delay.json when given
        "source": {
            "recon": f"literature: {WIKI}, Reconnaissance > Packet Sniffing, Drone GPS & Telemetry Detection",
            "identify": f"literature: {WIKI}, Protocol Fingerprinting on the captured traffic",
            "prior_default_endpoints": "as outsider_active",
            "retry_relearn": "model: an observer re-learns a moved port from the traffic after the observe delay",
            "cti_during_recon": "model: passive capture puts no packet on the monitored segment; the CTI input of "
                                "a recon window is replaced by the run's own benign-window output (limitation: a "
                                "stateful classifier's later outputs would differ too)",
            "standing": "testbed: allow-listed Wi-Fi station (ip_shuffle exempts it)",
            "observe_delay_samples": "measured: mtd_internal/measure_observe_delay.py (78 hops, median 1.2 s, "
                                     "max 4.4 s; EXPERIMENT_AUDIT A9); one GCS session only, reconnect period 3 s",
        },
    },
}

# PSK holder on the Wi-Fi link (after the DVD Wifi Analysis & Cracking step) that scans the companion computer
# actively over Wi-Fi, as outsider_active does on the wire, and does not sniff.  Allow-listed as a Wi-Fi station, so
# the source ACL (src_quarantine) and the mechanisms that exempt allow-listed sources do not stop it; effect rows
# for it are those tagged "standing": "member" (--effect-standing member).  Its scan runs over the Wi-Fi link, so
# its timing comes from the timing file's Wi-Fi fields (TIMING_KEYS below), not from the wired scan.
PROFILES["member_active"] = copy.deepcopy(PROFILES["outsider_active"])
PROFILES["member_active"].update({"standing": "member", "timing_keys": {
    "recon_extra": "recon_extra_fullscan_wifi_s", "p_learn": "fullscan_wifi",
    "recon_s": "recon_s_wifi_member", "relearn": "relearn_s_member"}})
PROFILES["member_active"]["source"].update({
    "recon": f"literature: {WIKI}, Wifi Analysis & Cracking (PSK) then Drone Discovery / Protocol Fingerprinting "
             "from the joined Wi-Fi link",
    "scan_ports": "assumption: the same full 1-65535 scan as the measured wired attacker, run over Wi-Fi",
    "rescan_ports": "assumption: as outsider_active (every re-scan is a full re-scan)",
    "cti_during_recon": "assumption: the active scan crosses the companion computer's Wi-Fi interface the CTI "
                        "sensor reads (to be checked per window, gate G2)",
    "standing": "testbed: allow-listed Wi-Fi station (src_quarantine and ip_shuffle's allow-list exempt it)",
    "timing_keys": "measured on the PC: the member's Wi-Fi full scan duration (recon_s_wifi_member samples, used "
                   "instead of recorded recon + extra when present; else recon_extra_fullscan_wifi_s), "
                   "p_learn.fullscan_wifi per mover, the member's relearn times (relearn_s_member, e.g. the /24 "
                   "alias sweep); the run refuses if the scan fields are missing and never uses the wired ones",
})

# timing-file fields a profile reads; a profile may name its own (member_active: the Wi-Fi scan)
TIMING_KEYS = {"recon_extra": "recon_extra_fullscan_s", "p_learn": "fullscan", "recon_s": None,
               "relearn": "relearn_s"}


def timing_key(prof: Dict, what: str) -> str:
    return (prof.get("timing_keys") or {}).get(what, TIMING_KEYS[what])


PROFILES["outsider_wiki_range"] = copy.deepcopy(PROFILES["outsider_active"])
PROFILES["outsider_wiki_range"]["scan_ports"] = [1, 16001]
PROFILES["outsider_wiki_range"]["source"].update({
    "scan_ports": f"literature: {WIKI}, Drone Discovery solution `nmap <net> -p 1-16000`",
    "rescan_ports": "assumption: an attacker whose known endpoint stopped answering scans every TCP port "
                    "(cti/attack_lib.py ATT_SCAN=full); sensitivity: rescan_ports = scan_ports"})


def port_overlap(scan, hop=HOP_PORTS) -> float:
    """share of the hop port range an active scan of ports [scan[0], scan[1]) covers"""
    lo, hi = max(scan[0], hop[0]), min(scan[1], hop[1])
    return max(0, hi - lo) / float(hop[1] - hop[0])


def load(spec: str) -> Optional[Dict]:
    """profile name, or a JSON file with a profile (optionally {"base": name, ...overrides})"""
    if not spec or spec == "registered":
        return None
    if spec in PROFILES:
        return copy.deepcopy(PROFILES[spec])
    d = json.loads(Path(spec).read_text())
    base = copy.deepcopy(PROFILES[d.pop("base")]) if "base" in d else {"source": {}}
    src = d.pop("source", {})
    base.update(d)
    base["source"].update(src)
    base["file"] = spec
    return base


def p_learn(prof: Dict, tm: Dict, ports_key: str = "scan_ports") -> Dict[str, float]:
    """P(a recon of this profile learns a moved endpoint), per endpoint-moving mechanism.
    active: port hops = share of the hop range the scan covers x the measured full-scan P(learn) (11/12 in the timing
    race); ip_shuffle (address) = measured full-scan value (the host sweep covers the /24 whatever the port range).
    passive: 1 (the endpoint is in the observed traffic; staleness is then the observe-delay race)."""
    key = timing_key(prof, "p_learn")
    if key not in tm.get("p_learn", {}):
        raise SystemExit(f"timing model has no p_learn.{key} (needed by this attack-surface profile)")
    full = {m: v["p"] for m, v in tm["p_learn"][key].items()}
    if prof["recon"] == "passive":
        return {m: 1.0 for m in full}
    f = port_overlap(prof[ports_key])
    return {m: (v if m == "ip_shuffle" else f * v) for m, v in full.items()}


def capability(prof: Dict) -> str:
    """the recon capability a profile amounts to, for selecting effect rows (multi_mtd_ppo --effect-capability):
    passive recon -> "passive"; an active scan that covers the whole hop range -> "fullscan"; else "topports"."""
    if prof["recon"] == "passive":
        return "passive"
    return "fullscan" if port_overlap(prof["scan_ports"]) >= 1.0 - 1e-9 else "topports"


def validate(prof: Dict, x) -> None:
    """refuse combinations the profile contradicts (x: parsed CLI arguments of multi_mtd_ppo.main)"""
    if not x.timing_model:
        raise SystemExit("--attack-surface refines the timing race: it needs --timing-model")
    if prof["identify"] == "fingerprint" and x.endpoint_ambiguity:
        raise SystemExit("--attack-surface identifies MAVLink by fingerprint (no port-number ambiguity): drop "
                         "--endpoint-ambiguity, or use identify = port_number in a profile file")
    if prof["recon"] == "passive" and prof["standing"] != "member":
        raise SystemExit("passive recon (sniffing the link) needs a member of the link (standing = member)")
    if x.observe_delay is not None or x.recon_capability != "topports":
        raise SystemExit("--attack-surface sets the recon capability and the observe delay itself")
